"""``$skill`` tags: host injects user-invocable skill bodies before the prompt."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from magimoire.remote.dispatch import RemoteDispatch


def _skill(name: str, *, user: bool = True) -> Any:
    return SimpleNamespace(
        name=name,
        invocation=SimpleNamespace(user_invocable=user),
    )


class _FakeRegistry:
    def get_skill(self, name: str) -> Any:
        return {
            "usable": _skill("usable"),
            "model-only": _skill("model-only", user=False),
            "user-only": _skill("user-only"),
        }.get(name)

    def load_for_user(self, name: str) -> str:
        return f"body of {name}"


class _Ctx:
    def __init__(self, registry: Any) -> None:
        self._registry = registry

    def get(self, name: str, default: Any = None, strict: bool = True) -> Any:
        if name == "skills_registry":
            return self._registry if self._registry is not None else default
        return default


def _inject(text: str) -> list[dict[str, Any]]:
    injected: list[dict[str, Any]] = []
    agent = SimpleNamespace(inject=injected.append)
    controllers = RemoteDispatch(_Ctx(_FakeRegistry()))
    controllers._session._inject_skill_tags(agent, [{"type": "text", "text": text}])
    return injected


def test_leading_tag_injects_skill_body() -> None:
    injected = _inject("$usable do the thing")
    assert len(injected) == 1
    text = injected[0]["content"][0]["text"]
    assert "body of usable" in text
    assert injected[0].get("source", {}).get("kind") == "skill-tag"


def test_mid_message_and_multiple_tags_inject_in_order() -> None:
    injected = _inject("write $usable code with $user-only flair")
    texts = [m["content"][0]["text"] for m in injected]
    assert len(texts) == 2
    assert "body of usable" in texts[0]
    assert "body of user-only" in texts[1]


def test_duplicate_tag_injects_once() -> None:
    injected = _inject("$usable and again $usable")
    assert len(injected) == 1


def test_unknown_and_model_only_tags_do_not_inject() -> None:
    assert _inject("$nope-skill hello") == []
    assert _inject("$model-only hello") == []


def test_non_skill_dollars_do_not_inject() -> None:
    assert _inject("costs $5, home is $HOME, template ${HOME}, word a$usable") == []


def test_punctuation_prefixed_dollars_do_not_inject() -> None:
    # Token-start means start-of-text or after whitespace only (composer parity).
    for text in (
        "x=$usable",
        "($usable)",
        "-$usable",
        "/$usable",
        "file.$usable",
        "PATH=$usable:/bin",
    ):
        assert _inject(text) == [], text


def test_agent_without_inject_is_noop() -> None:
    agent = SimpleNamespace()
    controllers = RemoteDispatch(_Ctx(_FakeRegistry()))
    controllers._session._inject_skill_tags(
        agent, [{"type": "text", "text": "$usable hi"}]
    )


def test_tag_in_non_text_block_is_ignored() -> None:
    injected: list[dict[str, Any]] = []
    agent = SimpleNamespace(inject=injected.append)
    controllers = RemoteDispatch(_Ctx(_FakeRegistry()))
    controllers._session._inject_skill_tags(
        agent, [{"type": "image", "text": "$usable"}]
    )
    assert injected == []


def test_duplicate_tag_across_blocks_injects_once() -> None:
    injected: list[dict[str, Any]] = []
    agent = SimpleNamespace(inject=injected.append)
    controllers = RemoteDispatch(_Ctx(_FakeRegistry()))
    controllers._session._inject_skill_tags(
        agent,
        [
            {"type": "text", "text": "$usable first"},
            {"type": "text", "text": "again $usable"},
        ],
    )
    assert len(injected) == 1


def test_no_registry_is_noop() -> None:
    injected: list[dict[str, Any]] = []
    agent = SimpleNamespace(inject=injected.append)
    controllers = RemoteDispatch(_Ctx(None))
    controllers._session._inject_skill_tags(
        agent, [{"type": "text", "text": "$usable hi"}]
    )
    assert injected == []


@pytest.mark.asyncio
async def test_prompt_injects_skill_before_user_message(tmp_path: Any) -> None:
    """End-to-end idle ordering: the skill notice precedes the user turn."""
    from pathlib import Path

    from magimoire import create_harness

    harness_ctx = create_harness(storage_dir=Path(tmp_path))
    await harness_ctx.flush()
    harness_ctx.provide("skills_registry", _FakeRegistry())
    controllers = RemoteDispatch(harness_ctx)
    await controllers.call(
        "session/prompt",
        {
            "sessionId": "tag-order",
            "text": "$usable hello there",
            "provider": "mock",
            "model": "mock",
        },
    )
    agent = controllers._state.agents["tag-order"]["agent"]
    await agent.when_idle()
    flat = [str(e.payload) for e in agent.session.events]
    skill_at = next(i for i, p in enumerate(flat) if "body of usable" in p)
    prompt_at = next(i for i, p in enumerate(flat) if "$usable hello there" in p)
    assert skill_at < prompt_at
