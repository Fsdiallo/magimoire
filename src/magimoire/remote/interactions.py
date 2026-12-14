"""Interaction bridge: approval/question parking for remote hosts."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, cast

from magimoire.agent.cancellation import AbortSignal
from magimoire.context.user_questions import UserQuestionError


class InteractionBridge:
    """Bridges pending approvals and user questions to UI decisions.

    DSH Web parity: the browser is the answerer. For every session with a live
    agent handle on the controller surface (i.e. a session the UI spawned),
    the bridge owns the ``approval/request`` waterfall and the user-question
    answerer seam, parks the request until a UI decision arrives over the
    remote method surface, and settles it. Requests from foreign sessions
    delegate to the next listener.
    """

    def __init__(self, on: Any, user_questions: Any, agents: dict[str, Any]) -> None:
        self._on = on
        self._user_questions = user_questions
        self._agents = agents
        self._approvals: dict[str, dict[str, Any]] = {}
        self._questions: dict[str, dict[str, Any]] = {}

    def attach(self) -> None:
        """Register the approval waterfall handler and question answerer."""
        self._on("approval/request", self._on_approval)
        if self._user_questions is not None:
            self._user_questions.register_answerer(self._answer_question)

    def _owned(self, session_id: Any) -> bool:
        return isinstance(session_id, str) and session_id in self._agents

    async def _on_approval(self, payload: Any, next_fn: Any) -> str:
        req = payload if isinstance(payload, Mapping) else {}
        session_id = getattr(getattr(req.get("agent"), "session", None), "id", None)
        if not self._owned(session_id):
            return cast(str, await next_fn(req))
        request_id = str(req.get("requestId", "") or "")
        if not request_id:
            return cast(str, await next_fn(req))
        pending: dict[str, Any] = {
            "sessionId": session_id,
            "future": asyncio.get_running_loop().create_future(),
            "snapshot": {
                "requestId": request_id,
                "toolName": str(req.get("toolName", "")),
                "callId": str(req.get("callId", "") or ""),
                "reason": str(req.get("reason", "") or ""),
            },
        }
        self._approvals[request_id] = pending
        try:
            return cast(str, await pending["future"])
        finally:
            self._approvals.pop(request_id, None)

    async def _answer_question(
        self, pending: Any, signal: AbortSignal | None, next_fn: Any = None
    ) -> Any:
        session_id = getattr(getattr(pending, "session", None), "id", None)
        if not self._owned(session_id):
            if next_fn is not None:
                return await next_fn(pending, signal)
            raise UserQuestionError("question from a foreign session", "NO_PROVIDER")
        call_id = str(getattr(pending, "call_id", "") or "")
        if not call_id:
            raise UserQuestionError("pending question has no call id", "NO_PROVIDER")
        waiter: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        record: dict[str, Any] = {
            "sessionId": session_id,
            "future": waiter,
            "questions": list(getattr(pending, "questions", []) or []),
        }
        self._questions[call_id] = record

        def _abort() -> None:
            if not waiter.done():
                waiter.set_exception(
                    UserQuestionError(
                        "The user dismissed the question", "ASK_CANCELLED"
                    )
                )

        disposer = signal.on_abort(_abort) if signal is not None else None
        try:
            return await waiter
        finally:
            if disposer is not None:
                disposer()
            self._questions.pop(call_id, None)

    def decide(self, request_id: str, outcome: str) -> bool:
        """Settle one parked approval; False when the id is unknown or closed."""
        pending = self._approvals.get(request_id)
        if pending is None:
            return False
        future: asyncio.Future[str] = pending["future"]
        if future.done():
            return False
        future.set_result(outcome)
        return True

    def answer(self, call_id: str, result: Any) -> bool:
        """Settle one parked question with parsed answers or a cancellation."""
        record = self._questions.get(call_id)
        if record is None:
            return False
        future: asyncio.Future[Any] = record["future"]
        if future.done():
            return False
        if isinstance(result, UserQuestionError):
            future.set_exception(result)
        else:
            future.set_result(result)
        return True

    def pending_for(self, session_id: str) -> dict[str, list[dict[str, Any]]]:
        """Snapshot the open approvals and questions of one session."""
        approvals = [
            record["snapshot"]
            for record in self._approvals.values()
            if record["sessionId"] == session_id and not record["future"].done()
        ]
        questions = [
            {"callId": call_id, "questions": record["questions"]}
            for call_id, record in self._questions.items()
            if record["sessionId"] == session_id and not record["future"].done()
        ]
        return {"approvals": approvals, "questions": questions}

    @staticmethod
    def parse_answers(params: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Validate an untrusted answer payload before it reaches the service."""
        answers = params.get("answers")
        if not isinstance(answers, list):
            raise TypeError("answers must be a list")
        parsed: list[dict[str, Any]] = []
        for item in answers:
            if not isinstance(item, Mapping):
                raise TypeError("each answer must be a record")
            answer_id = item.get("id")
            selected = item.get("selected", [])
            if not isinstance(answer_id, str) or not answer_id:
                raise ValueError("answer.id must be a non-empty string")
            if not isinstance(selected, list) or not all(
                isinstance(label, str) for label in selected
            ):
                raise ValueError("answer.selected must be an array of strings")
            row: dict[str, Any] = {"id": answer_id, "selected": selected}
            custom = item.get("custom")
            if custom is not None:
                if not isinstance(custom, str):
                    raise ValueError("answer.custom must be a string")
                row["custom"] = custom
            parsed.append(row)
        return parsed
