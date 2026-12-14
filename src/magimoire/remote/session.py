"""Remote session controllers: typed handlers over harness services."""

from __future__ import annotations

import asyncio
import base64
import inspect
import os
import re
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from magimoire.agent.cancellation import AbortSignal
from magimoire.context.user_questions import UserQuestionError
from magimoire.feedback.types import (
    FEEDBACK_CATEGORIES,
    SessionFeedbackRecordRequest,
)
from magimoire.llm.message import create_user_message
from magimoire.remote.interactions import InteractionBridge
from magimoire.remote.shared import (
    USER_APPROVAL_OUTCOMES,
    RemoteState,
    desktop_file_manager,
    is_desktop_host,
    require_owner,
    require_string,
    workspace_session,
)
from magimoire.session.events import EventType
from magimoire.session.export import export_session_ndjson
from magimoire.session.open_in import (
    detect_open_in_apps,
    launch_open_in_app,
    session_directory,
)

DEFAULT_WORKSPACE_MAX_BYTES = 1_048_576

_SKILL_TAG_RE = re.compile(r"(?<!\S)\$([a-z][a-z0-9_-]*)")

_REF_TAG_RE = re.compile(r'(?<!\S)@("[^"\n]*"|[^\s]+)')
_COMMAND_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")

BINARY_PREVIEW_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}

_DIFF_FILE_RE = re.compile(r"^diff --git ")

_DIFF_BINARY_PREFIX = "Binary files "

_DIFF_NEW_FILE_PREFIX = "diff --git /dev/null b/"


def _escape_attr(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _parse_diff_sections(text: str) -> list[list[str]]:
    """Split newline-terminated ``git diff`` text into per-file sections.

    Returns a list of line-lists, one per ``diff --git`` section, in the same
    order git emits them. Paths are deliberately not parsed from headers (they
    may be C-style quoted); callers match sections to numstat entries by order.
    """
    sections: list[list[str]] = []
    current: list[str] | None = None
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            if current is not None:
                sections.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        sections.append(current)
    return sections


class SessionControllers:
    def __init__(
        self,
        *,
        state: RemoteState,
        sessions: Any,
        fs: Any,
        attachments: Any,
        agent_registry: Any,
        agent_presets: Any,
        commands: Any,
        skills_registry: Any,
        session_title: Any,
        session_lists: Any,
        session_feedback: Any,
        profile_context_value: Any,
        desktop_host: Any,
        working_directory: Any,
        bridge: InteractionBridge | None,
    ) -> None:
        self._state = state
        self._sessions = sessions
        self._fs = fs
        self._attachments = attachments
        self._agent_registry = agent_registry
        self._agent_presets_svc = agent_presets
        self._commands = commands
        self._skills_registry_svc = skills_registry
        self._session_title = session_title
        self._session_lists_svc = session_lists
        self._session_feedback = session_feedback
        self._profile_context_value = profile_context_value
        self._desktop_host = desktop_host
        self._working_directory = working_directory
        self._bridge = bridge

    def _agent_presets(self) -> Any:
        service = self._agent_presets_svc
        if service is None:
            raise RuntimeError("agent preset registry is unavailable")
        return service

    @property
    def handlers(self) -> dict[str, Any]:
        return {
            "session/list": self.session_list,
            "session/get": self.session_get,
            "session/create": self.session_create,
            "session/close": self.session_close,
            "session/cancel": self.session_cancel,
            "session/prompt": self.session_prompt,
            "session/fork": self.session_fork,
            "session/history": self.session_history,
            "session/rename": self.session_rename,
            "session/export": self.session_export,
            "session/events": self.session_events,
            "workspace/stat": self.workspace_stat,
            "workspace/read": self.workspace_read,
            "workspace/changes": self.workspace_changes,
            "workspace/changes/close": self.workspace_changes_close,
            "workspace/changes/events": self.workspace_changes_events,
            "workspace/readBinary": self.workspace_read_binary,
            "workspace/list": self.workspace_list,
            "workspace/search": self.workspace_search,
            "workspace/diff": self.workspace_diff,
            "workspace/pinSession": self.workspace_pin_session,
            "workspace/unpinSession": self.workspace_unpin_session,
            "workspace/archiveSession": self.workspace_archive_session,
            "workspace/unarchiveSession": self.workspace_unarchive_session,
            "deliverables/list": self.deliverables_list,
            "present/host": self.present_host,
            "present/open": self.present_open,
            "openIn/apps": self.open_in_apps,
            "openIn/launch": self.open_in_launch,
            "feedback/record": self.feedback_record,
            "commands/list": self.commands_list,
            "commands/invoke": self.commands_invoke,
            "skills/list": self.skills_list,
            "agentPreset/catalog": self.agent_preset_catalog,
            "agentPreset/select": self.agent_preset_select,
            "agentPreset/current": self.agent_preset_current,
            "approval/decide": self.approval_decide,
            "question/answer": self.question_answer,
            "interactions/list": self.interactions_list,
        }

    async def session_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"sessions": list(self._sessions.list_sessions())}

    async def session_get(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        return {"sessionId": session.id, "events": len(session.events)}

    async def session_create(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = params.get("sessionId")
        session = self._sessions.create(
            session_id if isinstance(session_id, str) and session_id else None
        )
        return {"sessionId": session.id}

    async def session_close(self, params: dict[str, Any]) -> dict[str, bool]:
        session_id = require_string(params, "sessionId")
        handle = self._state.agents.pop(session_id, None)
        detached = self._sessions.close(session_id)
        if handle is not None:
            result = handle["dispose"]()
            if inspect.isawaitable(result):
                await result
        for key in [
            key for key in self._state.change_feeds if key.startswith(f"{session_id}:")
        ]:
            await self._close_feed(key)
        return {"closed": bool(handle is not None or detached)}

    async def session_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = require_string(params, "sessionId")
        handle = self._state.agents.get(session_id)
        if handle is None:
            return {"sessionId": session_id, "cancelled": False}
        handle["agent"].cancel({"kind": "user"})
        return {"sessionId": session_id, "cancelled": True}

    async def session_prompt(self, params: dict[str, Any]) -> dict[str, str]:
        session_id = require_string(params, "sessionId")
        text = require_string(params, "text")
        content = self._prompt_content(params, text)
        preset = params.get("preset")
        if preset is not None and not isinstance(preset, str):
            raise ValueError("preset must be a string")
        return await self._deliver_text(
            session_id,
            content,
            self._prompt_agent_options(params),
            str(preset) if preset else None,
        )

    async def session_fork(self, params: dict[str, Any]) -> dict[str, Any]:
        """Fork a live session at a durable boundary for an owner principal."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        self._not_archived(session)
        boundary = params.get("atSeq", params.get("boundary"))
        allow_migration = params.get("allowMigration", True)
        if not isinstance(allow_migration, bool):
            raise TypeError("allowMigration must be a boolean")
        if boundary is not None and (
            isinstance(boundary, bool)
            or not isinstance(boundary, int)
            or boundary < 0
            or boundary >= len(session.events)
        ):
            raise ValueError("boundary must name an existing event index")
        child_id = params.get("childSessionId")
        if child_id is not None and not isinstance(child_id, str):
            raise ValueError("childSessionId must be a string")
        child = self._sessions.fork(session, boundary, child_id)
        return {
            "sessionId": child.session_id,
            "forkedFrom": session_id,
            "boundary": boundary if boundary is not None else len(session.events),
        }

    async def session_history(self, params: dict[str, Any]) -> dict[str, Any]:
        """Return a bounded, ordered slice of a session log."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        self._not_archived(session)
        since = params.get("sinceSeq", 0)
        if isinstance(since, bool) or not isinstance(since, int) or since < 0:
            raise ValueError("sinceSeq must be a non-negative integer")
        limit = params.get("limit", 100)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 1000
        ):
            raise ValueError("limit must be between 1 and 1000")
        events = [
            {
                "seq": event.seq,
                "type": event.type,
                "payload": event.payload,
                "time": event.timestamp,
            }
            for event in session.events
            if event.seq >= since
        ][:limit]
        return {"sessionId": session_id, "events": events, "count": len(events)}

    async def session_rename(self, params: dict[str, Any]) -> dict[str, Any]:
        """Append a durable, user-sourced title that pins against retitling."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        title = require_string(params, "title")
        service = self._session_title
        if service is None:
            raise RuntimeError("session title service is unavailable")
        session = workspace_session(self._sessions, session_id)
        snapshot = service.rename(session, title)
        await self._sessions.flush(session)
        return {
            "sessionId": session_id,
            "title": str(snapshot.get("title", "")),
            "seq": int(snapshot.get("seq", 0)),
        }

    async def session_export(self, params: dict[str, Any]) -> dict[str, Any]:
        """Project a bounded NDJSON event trace for an owner."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        limit = params.get("limit", 500)
        session = workspace_session(self._sessions, session_id)
        return {
            "sessionId": session_id,
            "ndjson": export_session_ndjson(session, limit),
        }

    async def session_events(self, params: dict[str, Any]) -> dict[str, Any]:
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        since = params.get("sinceSeq", 0)
        if isinstance(since, bool) or not isinstance(since, int) or since < 0:
            raise ValueError("sinceSeq must be a non-negative integer")
        events = [
            {
                "type": event.type,
                "payload": event.payload,
                "seq": event.seq,
                "time": event.timestamp,
            }
            for event in session.events
            if event.seq >= since
        ]
        return {"sessionId": session_id, "events": events}

    async def workspace_stat(self, params: dict[str, Any]) -> dict[str, Any]:
        path = require_string(params, "path")
        info = await self._fs.stat(await self._fs.resolve(path))
        return {"exists": info is not None, "type": info.get("type") if info else None}

    async def workspace_read(self, params: dict[str, Any]) -> dict[str, Any]:
        path = require_string(params, "path")
        target = await self._fs.resolve(path)
        max_bytes = params.get("maxBytes", DEFAULT_WORKSPACE_MAX_BYTES)
        if (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or not 1 <= max_bytes <= DEFAULT_WORKSPACE_MAX_BYTES
        ):
            raise ValueError("maxBytes must be a positive bounded integer")
        info = await self._fs.stat(target)
        if info is not None and info.get("size", 0) > max_bytes:
            raise ValueError(
                f"workspace-file/too-large: {path} exceeds {max_bytes} bytes"
            )
        text = await self._fs.read_text(target)
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        offset = params.get("offset", 1)
        limit = params.get("limit", 200)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 1:
            raise ValueError("offset must be a 1-based line number")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 1000
        ):
            raise ValueError("limit must be between 1 and 1000")
        start = offset - 1
        page = lines[start : start + limit]
        return {
            "path": path,
            "text": "\n".join(page),
            "offset": offset,
            "lines": len(page),
            "eof": start + len(page) >= len(lines),
        }

    async def workspace_changes(self, params: dict[str, Any]) -> dict[str, Any]:
        """Observe one absolute path and return its version/absent frames."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        path_value = params.get("path")
        if path_value is not None and (
            not isinstance(path_value, str) or not path_value
        ):
            raise ValueError("path must be a non-empty string")
        since = params.get("sinceSeq", 0)
        if isinstance(since, bool) or not isinstance(since, int) or since < 0:
            raise ValueError("sinceSeq must be a non-negative integer")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        header = getattr(session, "header", {})
        cwd = header.get("cwd") if isinstance(header, dict) else None
        root = await self._fs.resolve(str(cwd or "."))
        target = await self._fs.resolve(path_value or str(cwd or "."))
        if not self._fs.contains(root, target):
            raise ValueError("path lies outside the session workspace")
        absolute = str(self._fs.process_path(target))
        key = f"{session_id}:{absolute}"

        async def _snapshot() -> dict[str, Any]:
            info = await self._fs.stat(target)
            if info is None:
                return {"kind": "absent", "absolutePath": absolute}
            return {
                "kind": "present",
                "absolutePath": absolute,
                "version": info.get("version"),
            }

        async with self._session_lock(session_id):
            feed = self._state.change_feeds.get(key)
            if feed is None:
                feed = {
                    "seq": 0,
                    "frames": [],
                    "signal": AbortSignal(),
                    "stop": None,
                    "last": None,
                }
                self._state.change_feeds[key] = feed
                loop = asyncio.get_running_loop()

                def _changed(_error: Exception | None) -> None:
                    async def _append() -> None:
                        if feed["signal"].aborted:
                            return
                        frame = await _snapshot()
                        self._append_change(feed, frame)

                    loop.create_task(_append())

                stop = await self._fs.watch(target, _changed, feed["signal"])
                feed["stop"] = stop
                self._append_change(feed, await _snapshot())
        frames = [frame for frame in feed["frames"] if frame["seq"] >= since]
        return {"sessionId": session_id, "absolutePath": absolute, "changes": frames}

    async def workspace_changes_close(self, params: dict[str, Any]) -> dict[str, Any]:
        """Stop one owned filesystem observation."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        absolute = require_string(params, "absolutePath")
        return {"closed": await self._close_feed(f"{session_id}:{absolute}")}

    async def workspace_changes_events(self, params: dict[str, Any]) -> dict[str, Any]:
        """Read the durable session-event change log (legacy feed)."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        since = params.get("sinceSeq", 0)
        if isinstance(since, bool) or not isinstance(since, int) or since < 0:
            raise ValueError("sinceSeq must be a non-negative integer")
        changes = [
            {"seq": event.seq, "payload": event.payload}
            for event in session.events
            if event.seq >= since and event.type == EventType.WORKSPACE_CHANGES
        ]
        return {"sessionId": session_id, "changes": changes}

    async def workspace_read_binary(self, params: dict[str, Any]) -> dict[str, Any]:
        """Read a bounded raw workspace file for an image/PDF/Office preview."""
        path = require_string(params, "path")
        max_bytes = params.get("maxBytes", DEFAULT_WORKSPACE_MAX_BYTES)
        if (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or not 1 <= max_bytes <= DEFAULT_WORKSPACE_MAX_BYTES
        ):
            raise ValueError("maxBytes must be a positive bounded integer")
        target = await self._fs.resolve(path)
        raw = await self._fs.read_bytes(target, None, max_bytes)
        suffix = os.path.splitext(path)[1].lower()
        return {
            "path": path,
            "mimeType": BINARY_PREVIEW_MIME_TYPES.get(
                suffix, "application/octet-stream"
            ),
            "base64": base64.b64encode(raw).decode("ascii"),
            "bytes": len(raw),
        }

    async def workspace_list(self, params: dict[str, Any]) -> dict[str, Any]:
        path = params.get("path", ".")
        if not isinstance(path, str) or not path:
            raise ValueError("path must be a non-empty string")
        entries = await self._fs.list_dir(await self._fs.resolve(path))
        return {"path": path, "entries": list(entries)}

    async def workspace_search(self, params: dict[str, Any]) -> dict[str, Any]:
        """Ranked @-mention candidates under a workspace root (dsh parity)."""
        path = params.get("path", ".")
        if not isinstance(path, str) or not path:
            raise ValueError("path must be a non-empty string")
        query = params.get("query", "")
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        search = getattr(self._fs, "search_workspace", None)
        if search is None:
            raise ValueError("workspace search is unavailable")
        entries = await search(await self._fs.resolve(path), query)
        return {"path": path, "query": query, "entries": entries}

    async def workspace_diff(self, params: dict[str, Any]) -> dict[str, Any]:
        """Return a real git diff (working tree vs HEAD) for the session workspace.

        Source of truth is the working tree compared against HEAD in the
        session workspace root. Untracked files are reported as full-file
        additions; binary files are marked without dumping bytes. Output is
        bounded by maxFiles/maxBytes with truncation flagged.
        """
        require_owner(params)
        session_id = require_string(params, "sessionId")
        path_value = params.get("path")
        if path_value is not None and (
            not isinstance(path_value, str) or not path_value
        ):
            raise ValueError("path must be a non-empty string")
        max_files = params.get("maxFiles", 50)
        if (
            isinstance(max_files, bool)
            or not isinstance(max_files, int)
            or not 1 <= max_files <= 200
        ):
            raise ValueError("maxFiles must be between 1 and 200")
        max_bytes = params.get("maxBytes", 65536)
        if (
            isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or not 1 <= max_bytes <= DEFAULT_WORKSPACE_MAX_BYTES
        ):
            raise ValueError("maxBytes must be a positive bounded integer")

        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        header = getattr(session, "header", {})
        cwd = header.get("cwd") if isinstance(header, dict) else None
        root = await self._fs.resolve(str(cwd or "."))
        target = await self._fs.resolve(path_value or str(cwd or "."))
        if not self._fs.contains(root, target):
            raise ValueError("path lies outside the session workspace")
        root_abs = str(self._fs.process_path(root))
        target_abs = str(self._fs.process_path(target))

        # Git pathspec relative to the repo root.
        if target_abs == root_abs:
            pathspec = ""
        else:
            pathspec = os.path.relpath(target_abs, root_abs).replace(os.sep, "/")

        changes: list[dict[str, Any]] = []
        truncated = False
        reason: str | None = None

        # Probe: is git available and is this a git repo?
        probe_stdout, _probe_stderr, _probe_rc, probe_reason = await self._run_git(
            root_abs, "rev-parse", "--is-inside-work-tree", timeout=10
        )
        if probe_reason is not None:
            reason = probe_reason
        elif probe_stdout.decode("utf-8", errors="replace").strip() != "true":
            reason = "not a git repository"
        else:
            changes, truncated, diff_reason = await self._collect_diff(
                root_abs, pathspec, max_files, max_bytes
            )
            if diff_reason is not None:
                reason = diff_reason

        return {
            "sessionId": session_id,
            "root": root_abs,
            "reason": reason,
            "truncated": truncated,
            "changes": changes,
        }

    async def workspace_pin_session(self, params: dict[str, Any]) -> dict[str, Any]:
        """Prepend one session to the durable pinned set (archived is refused)."""
        require_owner(params)
        state = self._session_lists().pin(require_string(params, "sessionId"))
        return {"pinnedSessionIds": state["pinnedSessionIds"]}

    async def workspace_unpin_session(self, params: dict[str, Any]) -> dict[str, Any]:
        """Remove one session from the durable pinned set (idempotent)."""
        require_owner(params)
        state = self._session_lists().unpin(require_string(params, "sessionId"))
        return {"pinnedSessionIds": state["pinnedSessionIds"]}

    async def workspace_archive_session(self, params: dict[str, Any]) -> dict[str, Any]:
        """Archive one idle session, dropping its pin (dsh activity gate)."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        state = self._session_lists().archive(
            session_id, active=session_id in self._state.agents
        )
        return {
            "archivedSessionIds": state["archivedSessionIds"],
            "pinnedSessionIds": state["pinnedSessionIds"],
        }

    async def workspace_unarchive_session(
        self, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Remove one session from the durable archived set (idempotent)."""
        require_owner(params)
        state = self._session_lists().unarchive(require_string(params, "sessionId"))
        return {
            "archivedSessionIds": state["archivedSessionIds"],
            "pinnedSessionIds": state["pinnedSessionIds"],
        }

    async def deliverables_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """Fold durable `deliverables/presented` events into UI rows."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = workspace_session(self._sessions, session_id)
        rows: list[dict[str, Any]] = []
        for event in session.events:
            if event.type != "deliverables/presented":
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            files = payload.get("files")
            if not isinstance(files, list):
                continue
            for file_index, item in enumerate(files):
                if not isinstance(item, dict):
                    continue
                path = item.get("path")
                if not isinstance(path, str) or not path:
                    continue
                description = item.get("description")
                row: dict[str, Any] = {
                    "sessionId": session_id,
                    "seq": event.seq,
                    "index": file_index,
                    "turn": payload.get("turn"),
                    "callId": str(payload.get("callId", "")),
                    "path": path,
                }
                if isinstance(description, str):
                    row["description"] = description
                rows.append(row)
        return {"deliverables": rows}

    async def present_host(self, params: dict[str, Any]) -> dict[str, Any]:
        """Truthful host metadata for native file actions."""
        require_owner(params)
        if is_desktop_host(self._profile_context_value, self._desktop_host):
            return {
                "available": True,
                "name": "magitech",
                "fileManager": desktop_file_manager(),
                "actions": ["open", "reveal"],
            }
        return {
            "available": True,
            "name": "magitech",
            "fileManager": None,
            "actions": ["open"],
        }

    async def present_open(self, params: dict[str, Any]) -> dict[str, Any]:
        """Resolve one declared deliverable to a confined workspace path."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        seq = params.get("seq")
        index = params.get("index")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise ValueError("seq must be a non-negative integer")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError("index must be a non-negative integer")
        action = params.get("action", "open")
        is_desktop = is_desktop_host(self._profile_context_value, self._desktop_host)
        if action == "reveal" and not is_desktop:
            raise ValueError("reveal is not available in the Web host")
        if action not in ("open", "reveal"):
            raise ValueError(f"unsupported present action: {action}")
        session = workspace_session(self._sessions, session_id)
        event = next(
            (
                row
                for row in session.events
                if row.seq == seq and row.type == "deliverables/presented"
            ),
            None,
        )
        if event is None:
            raise ValueError(f"deliverable event not found: {seq}")
        files = event.payload.get("files")
        if not isinstance(files, list) or index >= len(files):
            raise ValueError("deliverable index is out of range")
        row = files[index]
        path_value = row.get("path") if isinstance(row, dict) else None
        if not isinstance(path_value, str) or not path_value:
            raise ValueError("deliverable has no path")
        header = getattr(session, "header", {})
        cwd = header.get("cwd") if isinstance(header, dict) else None
        root = await self._fs.resolve(str(cwd or "."))
        target = await self._fs.resolve(path_value, {"cwd": str(cwd or ".")})
        if not self._fs.contains(root, target):
            raise ValueError("path lies outside the session workspace")
        absolute = str(self._fs.process_path(target))
        round_trip = self._fs.process_path_from_host_path(absolute)
        if (
            round_trip is None
            or str(self._fs.process_path(await self._fs.resolve(round_trip)))
            != absolute
        ):
            raise ValueError("path cannot be canonicalized safely")
        path_info = await self._fs.lstat(absolute)
        if path_info is not None and path_info.get("type") == "symlink":
            raise ValueError("symlinks cannot be opened")
        info = await self._fs.stat(target)
        if info is None or info.get("type") != "file":
            raise ValueError("deliverable is not a regular file")
        return {
            "sessionId": session_id,
            "seq": seq,
            "index": index,
            "action": action,
            "path": absolute,
            "name": str(path_value).rstrip("/").rsplit("/", 1)[-1],
        }

    async def open_in_apps(self, params: dict[str, Any]) -> dict[str, Any]:
        """List host applications the session directory can be opened with."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        directory = self._open_in_directory(session)
        return {
            "sessionId": session_id,
            "directory": directory,
            "apps": detect_open_in_apps() if directory else [],
        }

    async def open_in_launch(self, params: dict[str, Any]) -> dict[str, Any]:
        """Open the session directory in one detected host application."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        app_id = require_string(params, "appId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        directory = self._open_in_directory(session)
        if directory is None:
            raise ValueError(f"session has no working directory: {session_id}")
        launched = launch_open_in_app(app_id, directory)
        return {"sessionId": session_id, **launched}

    async def feedback_record(self, params: dict[str, Any]) -> dict[str, Any]:
        """Record UI feedback as a durable session event (dsh sessionFeedback/record)."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        text = params.get("text")
        if text is not None and not isinstance(text, str):
            raise ValueError("text must be a string")
        category = params.get("category")
        if category is not None and (
            not isinstance(category, str) or category not in FEEDBACK_CATEGORIES
        ):
            raise ValueError("category must be a supported feedback category")
        service = self._session_feedback
        if service is None:
            raise RuntimeError("feedback service is unavailable")
        result = service.record(
            SessionFeedbackRecordRequest(
                session_id=session_id, text=text, category=category
            )
        )
        payload = result.to_dict()
        return dict(payload) if isinstance(payload, dict) else {"recorded": False}

    async def commands_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        """Host-owned command vocabulary + prompt-trigger grammar for UIs."""
        commands = self._commands
        descriptors = commands.descriptors() if commands is not None else []
        return {
            "commands": [d.to_dict() for d in descriptors],
            "triggers": {
                "/": {
                    "placement": "leading",
                    "charset": "[a-z][a-z0-9_-]*",
                    "args": "rest-of-line",
                },
                "$": {
                    "placement": "token-start",
                    "charset": "[a-z][a-z0-9_-]*",
                    "unknown": "plain-text",
                },
                "@": {
                    "placement": "token-start",
                    "charset": "path",
                    "quoted": True,
                    "sessions": "id-or-title",
                },
            },
        }

    async def commands_invoke(self, params: dict[str, Any]) -> dict[str, str]:
        """Run a registered command by name (the interactive completion path).

        Dialogs in the UI collect input, then invoke the same host handler a
        prompt-text ``/name`` line would run — one implementation, lifecycle
        events included. Descriptors advertise which commands are interactive.
        """
        session_id = require_string(params, "sessionId")
        name = require_string(params, "name")
        if not _COMMAND_NAME_RE.fullmatch(name):
            raise ValueError("name must be a command name")
        commands = self._commands
        if commands is None:
            raise ValueError("command registry is unavailable")
        if not any(d.name == name for d in commands.descriptors()):
            raise ValueError(f"unknown command: {name}")
        raw_input = params.get("input")
        if raw_input is not None and not isinstance(raw_input, str):
            raise TypeError("input must be a string")
        line = f"/{name}" + (
            f" {raw_input.strip()}" if raw_input and raw_input.strip() else ""
        )
        return await self._deliver_text(
            session_id,
            [{"type": "text", "text": line}],
            self._prompt_agent_options(params),
            expect_command=True,
        )

    async def skills_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        registry = self._skills_registry()
        if registry is None:
            return {"skills": []}
        return {
            "skills": [
                {
                    "name": skill.name,
                    "description": skill.description,
                    "modelInvocable": skill.invocation.model_invocable,
                    "userInvocable": skill.invocation.user_invocable,
                }
                for skill in registry.list_skills()
            ]
        }

    async def agent_preset_catalog(self, params: dict[str, Any]) -> dict[str, Any]:
        """List the declarative presets and the deployment default."""
        require_owner(params)
        catalog = self._agent_presets().catalog()
        return dict(catalog) if isinstance(catalog, dict) else {}

    async def agent_preset_select(self, params: dict[str, Any]) -> dict[str, Any]:
        """Bind a live agent to a preset before its first turn."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        preset_id = require_string(params, "presetId")
        handle = self._state.agents.get(session_id)
        if handle is None:
            raise ValueError(f"no live agent for session: {session_id}")
        selected = await self._agent_presets().select(handle["agent"], preset_id)
        return {"sessionId": session_id, "preset": selected}

    async def agent_preset_current(self, params: dict[str, Any]) -> dict[str, Any]:
        """Read the preset selected for a live session."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        service = self._agent_presets()
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        return {
            "sessionId": session_id,
            "preset": service.preset_for_session(session),
        }

    async def approval_decide(self, params: dict[str, Any]) -> dict[str, Any]:
        """Settle one pending approval with a UI decision."""
        require_owner(params)
        request_id = require_string(params, "requestId")
        outcome = params.get("outcome")
        if outcome not in USER_APPROVAL_OUTCOMES:
            raise ValueError("outcome must be one of allowed-once, rejected, cancelled")
        if not self._interactions().decide(request_id, str(outcome)):
            raise ValueError(f"unknown approval request: {request_id}")
        return {"requestId": request_id, "outcome": outcome, "decided": True}

    async def question_answer(self, params: dict[str, Any]) -> dict[str, Any]:
        """Settle one pending user question with answers or a dismissal."""
        require_owner(params)
        call_id = require_string(params, "callId")
        bridge = self._interactions()
        if params.get("cancelled") is True:
            if not bridge.answer(
                call_id,
                UserQuestionError("The user dismissed the question", "ASK_CANCELLED"),
            ):
                raise ValueError(f"unknown user question: {call_id}")
            return {"callId": call_id, "cancelled": True}
        answers = bridge.parse_answers(params)
        if not bridge.answer(call_id, answers):
            raise ValueError(f"unknown user question: {call_id}")
        return {"callId": call_id, "answered": len(answers)}

    async def interactions_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """Snapshot the open approvals and questions of one session."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        return self._interactions().pending_for(session_id)

    @staticmethod
    def _not_archived(session: Any) -> None:
        header = getattr(session, "header", None)
        if isinstance(header, Mapping) and header.get("archived") is True:
            raise ValueError("archived sessions are read-only")

    def _session_lock(self, session_id: str) -> asyncio.Lock:
        lock = self._state.locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._state.locks[session_id] = lock
        return lock

    @staticmethod
    def _prompt_agent_options(params: Mapping[str, Any]) -> dict[str, Any]:
        """Resolve the agent options a prompt carries (provider/model/effort).

        Only keys explicitly present in ``params`` are returned; absent keys
        are omitted so the agent's current/default model is preserved.
        """
        options: dict[str, Any] = {}
        provider = params.get("provider")
        model = params.get("model")
        if provider:
            options["provider"] = provider
        if model:
            options["model"] = model
        effort = params.get("effort") or params.get("reasoningEffort")
        if isinstance(effort, str) and effort:
            options["reasoningEffort"] = effort
        return options

    def _prompt_content(
        self, params: Mapping[str, Any], text: str
    ) -> list[dict[str, Any]]:
        """Build the durable prompt content, admitting uploaded images."""
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        images = params.get("images")
        if images is None:
            return content
        if not isinstance(images, list):
            raise TypeError("images must be a list")
        store = self._attachments
        if store is None:
            raise ValueError("attachment store is unavailable")
        rows: list[dict[str, Any]] = []
        for image in images:
            if not isinstance(image, Mapping):
                raise TypeError("each image must be a record")
            data = image.get("data")
            media_type = image.get("mediaType")
            if not isinstance(data, str) or not data:
                raise ValueError("image.data must be a non-empty string")
            if not isinstance(media_type, str) or not media_type:
                raise ValueError("image.mediaType must be a non-empty string")
            row: dict[str, Any] = {"data": data, "mediaType": media_type}
            name = image.get("name")
            if isinstance(name, str) and name:
                row["name"] = name
            rows.append(row)
        for ref in store.save_images(rows):
            content.append(
                {
                    "type": "image",
                    "attachment": {
                        "id": ref.id,
                        "mediaType": ref.mediaType,
                        "size": ref.size,
                    },
                }
            )
        return content

    async def _deliver_text(
        self,
        session_id: str,
        content: list[dict[str, Any]],
        agent_options: dict[str, Any],
        preset: str | None = None,
        *,
        expect_command: bool = False,
    ) -> dict[str, str]:
        """Create or resume the session's agent and deliver one user message."""
        agents = self._agent_registry
        if agents is None:
            raise ValueError("agent registry is unavailable")
        async with self._session_lock(session_id):
            handle = self._state.agents.get(session_id)
            materialized = False
            if handle is None:
                if self._sessions.read(session_id) is not None:
                    handle = await agents.resume(
                        {"resumeSessionId": session_id, "agentOptions": agent_options}
                    )
                else:
                    create_options: dict[str, Any] = {
                        "sessionId": session_id,
                        "agentOptions": agent_options,
                    }
                    if preset:
                        create_options["meta"] = {"agentPreset": preset}
                    handle = await agents.create(create_options)
                self._state.agents[session_id] = handle
                materialized = True
            elif any(
                k in agent_options for k in ("provider", "model", "reasoningEffort")
            ):
                agent = handle["agent"]
                current = dict(agent.model.current() or {})
                selected = dict(current)
                for key in ("provider", "model", "reasoningEffort"):
                    if agent_options.get(key):
                        selected[key] = agent_options[key]
                if (
                    "provider" in selected
                    and "model" in selected
                    and selected != current
                ):
                    agent.model.select(selected)
            if preset and materialized:
                # Bind a prompt-carried preset before followup() starts the
                # first turn. Skip silently when the registry is unavailable
                # or the boundary already started: mid-session preset changes
                # belong to agentPreset/select, which errors visibly.
                presets = self._agent_presets_svc
                if presets is not None:
                    agent = handle["agent"]
                    boundary = agents.turn_boundary_of(agent.session)
                    clean = (
                        boundary.get("openTurnStartSeq") is None
                        and not boundary.get("lastTurn", 0) > 0
                    )
                    if clean:
                        await presets.select(agent, preset)

        if (
            len(content) == 1
            and content[0].get("type") == "text"
            and isinstance(content[0].get("text"), str)
            and content[0]["text"].lstrip().startswith("/")
        ):
            commands = self._commands
            raw_cmd = content[0]["text"].strip()
            cmd_name = raw_cmd.split(maxsplit=1)[0].lstrip("/").lower()
            if commands is not None and any(
                str(desc.name).lower() == cmd_name for desc in commands.descriptors()
            ):
                cmd_exec = await commands.execute(handle["agent"], raw_cmd)
                cmd_text = (
                    str(cmd_exec.result.text)
                    if cmd_exec is not None and getattr(cmd_exec, "result", None)
                    else ""
                )
                cmd_kind = (
                    str(cmd_exec.result.kind)
                    if cmd_exec is not None and getattr(cmd_exec, "result", None)
                    else "success"
                )
                return {
                    "sessionId": session_id,
                    "messageId": f"cmd-{uuid.uuid4().hex}",
                    "commandResult": cmd_text,
                    "commandResultKind": cmd_kind,
                }

        if expect_command:
            raise ValueError("command did not dispatch")
        self._inject_skill_tags(handle["agent"], content)
        await self._annotate_ref_tags(handle["agent"], content, session_id)
        message = create_user_message(content=content, source={"kind": "user-rpc"})
        handle["agent"].followup(message)
        return {"sessionId": session_id, "messageId": str(message.get("id", ""))}

    def _inject_skill_tags(self, agent: Any, content: list[dict[str, Any]]) -> None:
        """Inject bodies for ``$name`` skill tags in the prompt text.

        Each unique tag naming a user-invocable skill is loaded via the
        registry's ``load_for_user`` and injected ahead of the user message,
        so the model sees the skill instructions before the prompt. Unknown
        names and non-user-invocable skills are left as plain text. When the
        agent is busy the notice is claimed by the current turn's next step,
        so the injected text tells the model to wait for the tagged message.
        """
        registry = self._skills_registry()
        inject = getattr(agent, "inject", None)
        if registry is None or not callable(inject):
            return
        names: list[str] = []
        for block in content:
            if block.get("type") != "text" or not isinstance(block.get("text"), str):
                continue
            for name in _SKILL_TAG_RE.findall(block["text"]):
                if name not in names:
                    names.append(name)
        for name in names:
            skill = registry.get_skill(name)
            if skill is None or not getattr(
                getattr(skill, "invocation", None), "user_invocable", False
            ):
                continue
            body = registry.load_for_user(name).replace("</skill>", "<\\/skill>")
            notice = create_user_message(
                content=[
                    {
                        "type": "text",
                        "text": (
                            f'The user tagged skill "{name}" for their next '
                            "message. Apply these instructions when that "
                            f'message arrives; do not act on them alone.\n<skill name="{name}">\n{body}\n</skill>'
                        ),
                    }
                ],
                source={"kind": "skill-tag", "name": name},
            )
            inject(notice)

    def _skills_registry(self) -> Any | None:
        return self._skills_registry_svc

    async def _annotate_ref_tags(
        self, agent: Any, content: list[dict[str, Any]], session_id: str
    ) -> None:
        """Validate ``@`` file/session tags and inject reference notices.

        Existence and kind only — never contents (the model reads files with
        its tools). Relative paths resolve against the session header ``cwd``
        when present, else the fs provider's configured cwd. Unknown names
        annotate as missing files so typos surface. Best-effort by design:
        annotation failures never lose the user prompt.
        """
        inject = getattr(agent, "inject", None)
        fs = self._fs
        if not callable(inject) or fs is None:
            return
        tokens: list[str] = []
        for block in content:
            if block.get("type") != "text" or not isinstance(block.get("text"), str):
                continue
            for raw in _REF_TAG_RE.findall(block["text"]):
                token = raw[1:-1] if raw.startswith('"') else raw.rstrip(".,;:!?)]}")
                if token and token not in tokens:
                    tokens.append(token)
        if not tokens:
            return
        sessions = self._sessions
        header: dict[str, Any] = {}
        session_ids: list[str] = []
        if sessions is not None:
            try:
                session = sessions.read(session_id)
                raw_header = getattr(session, "header", None)
                if isinstance(raw_header, dict):
                    header = raw_header
            except Exception:  # noqa: BLE001 - annotation is best-effort
                header = {}
            try:
                session_ids = [str(s) for s in sessions.list_sessions()]
            except Exception:  # noqa: BLE001 - annotation is best-effort
                session_ids = []
        cwd = header.get("cwd") if isinstance(header.get("cwd"), str) else None
        resolve_opts = {"cwd": cwd} if cwd else None
        try:
            root = await fs.resolve(cwd or ".", resolve_opts)
        except Exception:  # noqa: BLE001 - annotation is best-effort
            return
        prefix = (
            "The user referenced the following in their next message. "
            "Resolve contents with your tools when it arrives; do not act "
            "on references alone.\n"
        )

        def _session_title(sid: str) -> str:
            try:
                other = sessions.read(sid) if sessions is not None else None
            except Exception:  # noqa: BLE001 - annotation is best-effort
                return ""
            other_header = getattr(other, "header", None)
            if isinstance(other_header, dict):
                title = other_header.get("title")
                return title if isinstance(title, str) else ""
            return ""

        for token in tokens:
            notice_text: str | None = None
            matched_id = token if token in session_ids else None
            matched_title = ""
            if matched_id is None:
                for sid in session_ids:
                    if _session_title(sid) == token:
                        matched_id = sid
                        matched_title = token
                        break
            if matched_id is not None:
                notice_text = (
                    f'<session-reference id="{_escape_attr(matched_id)}"'
                    f' title="{_escape_attr(matched_title or matched_id)}"/>'
                )
            else:
                try:
                    target = await fs.resolve(token, resolve_opts)
                    info = await fs.stat(target) if fs.contains(root, target) else None
                except Exception:  # noqa: BLE001 - annotation is best-effort
                    info = None
                if info is None:
                    notice_text = (
                        f'<file-reference path="{_escape_attr(token)}" exists="false"/>'
                    )
                else:
                    attrs = f'path="{_escape_attr(token)}" exists="true"'
                    ftype = info.get("type") if isinstance(info, dict) else None
                    if ftype:
                        attrs += f' type="{_escape_attr(str(ftype))}"'
                    notice_text = f"<file-reference {attrs}/>"
            try:
                inject(
                    create_user_message(
                        content=[{"type": "text", "text": prefix + notice_text}],
                        source={"kind": "ref-tag", "name": token},
                    )
                )
            except Exception:  # noqa: BLE001, S112 - annotation is best-effort
                continue

    @staticmethod
    def _append_change(feed: dict[str, Any], frame: dict[str, Any]) -> None:
        if feed["signal"].aborted:
            return
        last = feed["last"]
        if last is not None and {k: v for k, v in last.items() if k != "seq"} == {
            k: v for k, v in frame.items() if k != "seq"
        }:
            return
        feed["seq"] += 1
        feed["frames"].append({**frame, "seq": feed["seq"]})
        feed["last"] = frame

    async def _close_feed(self, key: str) -> bool:
        feed = self._state.change_feeds.pop(key, None)
        if feed is None:
            return False
        feed["signal"].abort()
        stop = feed.get("stop")
        if callable(stop):
            result = stop()
            if hasattr(result, "__await__"):
                await result
        return True

    async def _run_git(
        self, root_abs: str, *args: str, timeout: int = 30
    ) -> tuple[bytes, bytes, int, str | None]:
        """Run one git command in *root_abs*.

        Returns ``(stdout, stderr, returncode, error_reason)``. On any
        failure (spawn error, timeout, or non-zero exit) ``error_reason``
        is non-empty and includes the error detail / stderr snippet.
        """
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                "-C",
                root_abs,
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except (OSError, TimeoutError) as exc:
            return b"", str(exc).encode(), -1, f"git {' '.join(args)} failed: {exc}"
        if proc.returncode != 0:
            snippet = stderr.decode("utf-8", errors="replace").strip()[:200]
            rc = proc.returncode if proc.returncode is not None else -1
            return (
                stdout,
                stderr,
                rc,
                f"git failed (exit {rc}): {snippet}",
            )
        rc = proc.returncode if proc.returncode is not None else -1
        return stdout, stderr, rc, None

    async def _collect_diff(
        self, root_abs: str, pathspec: str, max_files: int, max_bytes: int
    ) -> tuple[list[dict[str, Any]], bool, str | None]:
        """Collect per-file git diff entries, bounded by max_files/max_bytes.

        Returns ``(changes, truncated, reason)``. On any git failure
        ``reason`` is non-empty and ``changes`` is empty.

        Paths come from ``git diff --numstat -z`` (verbatim, NUL-terminated).
        Diff sections come from ``git diff --no-color`` (newline-terminated)
        and are matched to numstat entries by output order — git emits both in
        the same sorted order, so this avoids parsing C-style quoted paths
        from diff headers.
        """
        changes: list[dict[str, Any]] = []
        truncated = False
        reason: str | None = None

        # Line counts per file via numstat -z (also flags binary files).
        numstat_args = ["diff", "--numstat", "-z", "HEAD"]
        if pathspec:
            numstat_args.extend(["--", pathspec])
        ns_stdout, _ns_stderr, _ns_rc, ns_reason = await self._run_git(
            root_abs, *numstat_args, timeout=30
        )
        head_reason: str | None = None
        if ns_reason is not None:
            # Unborn repo (no HEAD commit): no tracked changes, but
            # untracked files may still be reported via ls-files below.
            ns_stderr_text = _ns_stderr.decode("utf-8", errors="replace")
            if "HEAD" in ns_stderr_text or "unknown revision" in ns_stderr_text:
                head_reason = ns_reason
                ns_reason = None
            else:
                return [], False, ns_reason

        counts: dict[str, tuple[int, int, bool]] = {}
        numstat_paths: list[str] = []
        for record in ns_stdout.decode("utf-8", errors="replace").split("\0"):
            if not record:
                continue
            parts = record.split("\t")
            if len(parts) < 3:
                continue
            added_raw, removed_raw, path = parts[0], parts[1], parts[2]
            is_binary = added_raw == "-" and removed_raw == "-"
            added = 0 if is_binary else int(added_raw)
            removed = 0 if is_binary else int(removed_raw)
            counts[path] = (added, removed, is_binary)
            numstat_paths.append(path)

        # Unified diff text, split into per-file sections (newline-terminated).
        diff_args = ["diff", "--no-color", "HEAD"]
        if pathspec:
            diff_args.extend(["--", pathspec])
        diff_stdout, _diff_stderr, _diff_rc, diff_reason = await self._run_git(
            root_abs, *diff_args, timeout=30
        )
        if diff_reason is not None:
            diff_stderr_text = _diff_stderr.decode("utf-8", errors="replace")
            if "HEAD" in diff_stderr_text or "unknown revision" in diff_stderr_text:
                if head_reason is None:
                    head_reason = diff_reason
                diff_reason = None
                sections: list[list[str]] = []
            else:
                return [], False, diff_reason
        else:
            sections = _parse_diff_sections(
                diff_stdout.decode("utf-8", errors="replace")
            )

        # Capture the first HEAD-related error as the result reason.
        reason = head_reason

        seen_paths: set[str] = set()
        total_bytes = 0

        for i, section_lines in enumerate(sections):
            # Match section to numstat path by output order.
            path = numstat_paths[i] if i < len(numstat_paths) else f"__unmatched__{i}"
            seen_paths.add(path)
            if len(changes) >= max_files:
                truncated = True
                break
            added, removed, is_binary = counts.get(path, (0, 0, False))
            section_text = "\n".join(section_lines)
            section_bytes = len(section_text.encode("utf-8"))
            if total_bytes + section_bytes > max_bytes and changes:
                truncated = True
                break
            changes.append(
                {
                    "path": path,
                    "added": added,
                    "removed": removed,
                    "diff": "" if is_binary else section_text,
                    "binary": is_binary,
                    "untracked": False,
                }
            )
            total_bytes += section_bytes

        # Untracked files: report as full-file additions (NUL-terminated).
        ls_args = ["ls-files", "-z", "--others", "--exclude-standard"]
        if pathspec:
            ls_args.extend(["--", pathspec])
        ls_stdout, _ls_stderr, _ls_rc, ls_reason = await self._run_git(
            root_abs, *ls_args, timeout=30
        )
        if ls_reason is not None:
            return [], False, ls_reason

        untracked = [
            p for p in ls_stdout.decode("utf-8", errors="replace").split("\0") if p
        ]

        for path in untracked:
            if len(changes) >= max_files:
                truncated = True
                break
            if path in seen_paths:
                continue
            full = os.path.join(root_abs, path)
            # Size guard before reading: never load a whole oversized file.
            try:
                file_size = os.path.getsize(full)
            except OSError:
                continue
            remaining = max_bytes - total_bytes
            if remaining <= 0:
                truncated = True
                break
            if file_size > remaining:
                truncated = True
                break
            try:
                data = await asyncio.to_thread(Path(full).read_bytes)
            except OSError:
                continue
            # Detect binary via a null-byte sample.
            if b"\0" in data[:8192]:
                changes.append(
                    {
                        "path": path,
                        "added": 0,
                        "removed": 0,
                        "diff": "",
                        "binary": True,
                        "untracked": True,
                    }
                )
                total_bytes += 0
                continue
            content = data.decode("utf-8", errors="replace")
            lines = content.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            diff_lines = [_DIFF_NEW_FILE_PREFIX + path, "new file mode 100644"]
            diff_lines.extend("+" + line for line in lines)
            section_text = "\n".join(diff_lines)
            section_bytes = len(section_text.encode("utf-8"))
            if total_bytes + section_bytes > max_bytes and changes:
                truncated = True
                break
            changes.append(
                {
                    "path": path,
                    "added": len(lines),
                    "removed": 0,
                    "diff": section_text,
                    "binary": False,
                    "untracked": True,
                }
            )
            total_bytes += section_bytes

        return changes, truncated, reason

    def _open_in_directory(self, session: Any) -> str | None:
        """Working directory for Open-in: header cwd, else the directory service."""
        directory = session_directory(session)
        if directory is not None:
            return directory
        service = self._working_directory
        if service is None:
            return None
        value = service.get(session)
        return str(value) if value else None

    def _session_lists(self) -> Any:
        service = self._session_lists_svc
        if service is None:
            raise RuntimeError("session list registry is unavailable")
        return service

    def _interactions(self) -> InteractionBridge:
        if self._bridge is None:
            raise RuntimeError("interactions are not enabled on this surface")
        return self._bridge
