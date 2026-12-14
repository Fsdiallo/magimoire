"""Image offload executor for the compaction seam.

Ports ``@deepseek-ai/dsh-compaction-image-offload`` from the pinned dsh source
(``packages/compaction/compaction-image-offload/src``). When an image-capable
route fails a request with ``IMAGE_OFFLOAD_REQUIRED``, a durable
``image/offload`` decision selects the oldest retained input occurrences and
the request is retried. Every later request renders those occurrences as
placeholder text through the session surface fold.
"""

from __future__ import annotations

from typing import Any

from animas import Context, EventMode

from magimoire.llm.error import IMAGE_OFFLOAD_REQUIRED_CODE
from magimoire.session.surface import offload_message_images


def offload_oldest_images(
    session: Any, source_event_seqs: list[int], count: int
) -> bool:
    """Log permanent omission of the oldest retained input-image occurrences."""
    targets: list[dict[str, Any]] = []
    for seq in source_event_seqs:
        if count == 0:
            break
        event = session.event_at(seq)
        if event is None or event.type not in ("user/message", "tool/result"):
            continue
        # Read the PROJECTED message so earlier offloads are visible; raw
        # payloads never carry the derived ``offloaded`` marks.
        message = session.derive_event_message(event)
        if not isinstance(message, dict):
            continue
        image_indexes: list[int] = []
        image_index = 0
        for block in message.get("content", []):
            if count == 0:
                break
            if isinstance(block, dict) and block.get("type") == "image":
                if block.get("offloaded") is not True:
                    image_indexes.append(image_index)
                    count -= 1
                image_index += 1
        if image_indexes:
            targets.append({"seq": seq, "imageIndexes": image_indexes})
    if not targets:
        return False
    session.append("image/offload", {"targets": targets})
    return True


def apply(ctx: Context, config: dict[str, Any] | None = None, **kwargs: Any) -> None:
    """Install the request-error recovery listener for image offload."""
    del config, kwargs

    def _on_error(payload: dict[str, Any], next_fn: Any) -> Any:
        failure = payload.get("failure")
        if not isinstance(failure, dict):
            return next_fn()
        if failure.get("code") != IMAGE_OFFLOAD_REQUIRED_CODE:
            return next_fn()
        count = failure.get("offloadImages")
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            return next_fn()
        session = payload.get("session")
        if session is None:
            agent = payload.get("agent")
            session = getattr(agent, "session", None)
        if session is None:
            return next_fn()
        signal = payload.get("signal")
        if signal is not None:
            signal.throw_if_aborted()
        if offload_oldest_images(session, session.surface_nodes(), count):
            return {"kind": "retry"}
        return next_fn()

    ctx.on("agent/request-error", _on_error, mode=EventMode.WATERFALL, prepend=True)


apply.inject = ["sessions"]  # type: ignore[attr-defined]

__all__ = [
    "IMAGE_OFFLOAD_REQUIRED_CODE",
    "apply",
    "offload_message_images",
    "offload_oldest_images",
]
