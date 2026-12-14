"""Shared execution for model-backed session-title providers.

Mirrors dsh's ``session-title-llm`` package (``executeSessionTitleLlm``):
route preparation, the output-token cap, the end-to-end deadline,
cancellation, and stream assembly live here, once, for both title
providers. Title wording, framing, and output interpretation stay with
each provider (see ``title_first_prompt.title_from_response``).

One ``session/title-llm-request`` event per provider call is appended by
the provider before dispatch (unchanged wire shape, ADR 0028).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from magimoire.agent.cancellation import AbortError, AbortSignal
from magimoire.llm.assembler import BlockAssembler
from magimoire.llm.call_config import ConfigureCall, LlmCallConfig
from magimoire.llm.types import ContentBlock, GenerateOptions

if TYPE_CHECKING:
    from magimoire.llm.service import PreparedLlmCall


class TitleLlm(Protocol):
    """The narrow LLM seam one title call needs: one prepared call."""

    async def prepare_call(
        self,
        config: LlmCallConfig,
        signal: AbortSignal | None = None,
        configure: ConfigureCall | None = None,
    ) -> PreparedLlmCall:
        """Bind one exact route to a dispatchable prepared call."""
        ...


@dataclass(frozen=True)
class TitleLlmResponse:
    """Assembled auxiliary model response for a provider to interpret."""

    blocks: tuple[ContentBlock, ...]
    finish_kind: str


async def execute_title_llm(
    llm: TitleLlm,
    *,
    route: Mapping[str, str],
    system: str,
    messages: Sequence[Mapping[str, Any]],
    max_output_tokens: int,
    timeout_ms: int,
    signal: AbortSignal,
) -> TitleLlmResponse:
    """Execute one prepared auxiliary title request and assemble its stream.

    Raises ``TimeoutError`` when the deadline passes, ``AbortError`` on an
    aborted finish, and ``RuntimeError`` (carrying the failure ``code``
    when present) on an error finish; operational adapter failures
    propagate unchanged.
    """

    async def _run() -> TitleLlmResponse:
        config: LlmCallConfig = {
            "provider": route["provider"],
            "model": route["model"],
            "maxTokens": max_output_tokens,
        }
        prepared = await llm.prepare_call(config, signal)
        options: GenerateOptions = {
            **prepared.config,
            "messages": list(messages),  # type: ignore[typeddict-item]
            "system": system,
            "signal": signal,
            "purpose": "session-title",
        }
        assembler = BlockAssembler()
        async for chunk in prepared.stream(options):
            signal.throw_if_aborted()
            assembler.push(chunk)
        signal.throw_if_aborted()
        finish = assembler.finish
        kind = finish.get("kind", "stop")
        if kind == "aborted":
            failure = finish.get("failure")
            detail = failure if isinstance(failure, Mapping) else {}
            message = detail.get("message")
            raise AbortError(
                message
                if isinstance(message, str) and message
                else "session-title-llm: title model request aborted"
            )
        if kind == "error":
            failure = finish.get("failure")
            detail = failure if isinstance(failure, Mapping) else {}
            message = detail.get("message")
            error = RuntimeError(
                message
                if isinstance(message, str) and message
                else "session-title-llm: title model request failed"
            )
            error.code = detail.get("code")  # type: ignore[attr-defined]
            raise error
        return TitleLlmResponse(blocks=tuple(assembler.blocks()), finish_kind=kind)

    try:
        return await asyncio.wait_for(_run(), timeout=timeout_ms / 1000)
    except TimeoutError as err:
        raise TimeoutError(
            f"session-title-llm: title model request timed out after {timeout_ms} ms"
        ) from err


__all__ = ["TitleLlm", "TitleLlmResponse", "execute_title_llm"]
