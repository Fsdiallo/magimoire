"""Consumer probe: the Magilingua check tool through the Magimoire seam.

Mounts the real ``magilingua-check-tool`` component (published by
Magirunes) through Magimoire's directory-discovery seam and executes
``magilingua_check`` against a real ``magilingua`` binary under the
default bundle's subprocess/sandbox services.

This module is deliberately dependency-free in both directions:

- Magimoire does not depend on Magirunes (see
  ``magimoire.web.search_provider``), so the suite skips cleanly when
  ``magirunes`` is not installed here. To run it locally:
  ``uv pip install magirunes==0.4.4`` then
  ``uv run --no-sync pytest tests/integration/test_magilingua_probe.py``.
- The binary is located via ``$MAGILINGUA_BIN``, ``PATH``, or a
  sibling workspace checkout (``magilingua/target/{release,debug}``);
  absent everywhere, the tests skip instead of failing. The
  deterministic contract tests for the tool itself live in Magirunes
  and run in that repo's CI.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip(
    "magirunes.tools.magilingua",
    reason="magirunes not installed in this environment (see module docstring)",
)

from animas import FiberState

from magimoire import create_harness
from magimoire.session.events import ToolCallData

_SANDBOX_SKIP_CODES = {"sandbox_not_enforcing", "sandbox_unavailable"}


def _find_magilingua_bin() -> Path | None:
    env_bin = os.environ.get("MAGILINGUA_BIN")
    if env_bin:
        candidate = Path(env_bin)
        return candidate if candidate.is_file() else None
    on_path = shutil.which("magilingua")
    if on_path:
        return Path(on_path)
    here = Path(__file__).resolve()
    for parent in here.parents:
        for profile in ("release", "debug"):
            candidate = parent / "magilingua" / "target" / profile / "magilingua"
            if candidate.is_file():
                return candidate
    return None


@pytest.fixture
def magilingua_bin() -> Path:
    found = _find_magilingua_bin()
    if found is None:
        pytest.skip(
            "magilingua binary not found; build magilingua or set MAGILINGUA_BIN"
        )
    return found


def _component_tools_dir() -> Path:
    spec = importlib.util.find_spec("magirunes.tools.magilingua")
    assert spec is not None and spec.submodule_search_locations is not None
    return Path(next(iter(spec.submodule_search_locations))).parent


async def _mounted_harness(magilingua_bin: Path) -> Any:
    ctx = create_harness()
    await ctx.flush()
    manifests = ctx.components.discover(_component_tools_dir())
    manifest = next(m for m in manifests if m.name == "magilingua-check-tool")
    fiber = ctx.components.mount_component(
        manifest, config={"executable": str(magilingua_bin)}
    )
    await ctx.flush()
    assert fiber.state == FiberState.ACTIVE
    assert ctx.tools.get("magilingua_check") is not None
    return ctx


async def _execute(
    ctx: Any, call_id: str, source: str, tool_name: str = "magilingua_check"
) -> dict[str, Any]:
    result = await ctx.tools.execute(
        ToolCallData(
            call_id=call_id,
            name=tool_name,
            arguments={"source": source},
        )
    )
    assert not result.is_error, result.content
    payload = json.loads(result.content)
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict) and error.get("code") in _SANDBOX_SKIP_CODES:
        pytest.skip(f"host sandbox does not enforce here: {error.get('code')}")
    return payload


@pytest.mark.asyncio
async def test_magilingua_check_probe_valid_and_invalid(
    magilingua_bin: Path,
) -> None:
    """Real binary: valid source checks clean; a type error is structured."""
    ctx = await _mounted_harness(magilingua_bin)

    valid = await _execute(ctx, "probe-valid", 'fn main() { print("hello") }\n')
    assert valid["ok"] is True
    assert valid["diagnostics"] == []

    invalid = await _execute(ctx, "probe-invalid", 'fn main() { let x: Int = "hi" }\n')
    assert invalid["ok"] is False
    assert invalid["diagnostics"][0]["code"] == "E0302"


@pytest.mark.asyncio
async def test_magilingua_check_probe_oversized_source(
    magilingua_bin: Path,
) -> None:
    """The host bound rejects oversized source before invoking the binary."""
    ctx = await _mounted_harness(magilingua_bin)
    payload = await _execute(ctx, "probe-oversized", "x" * 40_000)
    assert payload["error"]["code"] == "source_too_large"


@pytest.mark.asyncio
async def test_magilingua_run_probe_valid_trap_and_confined_fs(
    magilingua_bin: Path,
) -> None:
    """Real binary through ``magilingua_run``: output, trap, confinement.

    Skips on magirunes releases predating the run tool.
    """
    ctx = await _mounted_harness(magilingua_bin)
    if ctx.tools.get("magilingua_run") is None:
        pytest.skip("installed magirunes predates magilingua_run")

    valid = await _execute(
        ctx,
        "run-valid",
        'fn main() { print("hello") }\n',
        tool_name="magilingua_run",
    )
    assert valid["ok"] is True
    assert valid["output"] == "hello\n"
    assert valid["trap"] is None

    trap = await _execute(
        ctx,
        "run-trap",
        "fn main() { print(str(1 / 0)) }\n",
        tool_name="magilingua_run",
    )
    assert trap["ok"] is False
    assert trap["trap"]["code"] == "E0602"

    confined = await _execute(
        ctx,
        "run-fs-confined",
        "fn main() effects(io, fs) {\n"
        '    match write_file("note.txt", "confined") {\n'
        '        Result.Ok(_) => print("wrote"),\n'
        "        Result.Err(e) => print(e),\n"
        "    }\n"
        '    match read_file("note.txt") {\n'
        "        Result.Ok(t) => print(t),\n"
        "        Result.Err(e) => print(e),\n"
        "    }\n"
        "}\n",
        tool_name="magilingua_run",
    )
    assert confined["ok"] is True
    assert confined["output"] == "wrote\nconfined\n"

    escape = await _execute(
        ctx,
        "run-fs-escape",
        "fn main() effects(io, fs) {\n"
        '    match read_file("../agent_input.magilingua") {\n'
        '        Result.Ok(_) => print("escaped"),\n'
        "        Result.Err(e) => print(e),\n"
        "    }\n"
        "}\n",
        tool_name="magilingua_run",
    )
    # Confinement is enforced by Magilingua's sandbox, so an
    # escaping path is a trap on every host that enforces.
    assert escape["ok"] is False
    assert escape["trap"]["code"] == "E0703"

    denied_time = await _execute(
        ctx,
        "run-time-denied",
        "fn main() { print(str(clock_ms())) }\n",
        tool_name="magilingua_run",
    )
    assert denied_time["ok"] is False
    assert denied_time["trap"]["code"] == "E0401"

    oversized = await _execute(
        ctx, "run-oversized", "x" * 40_000, tool_name="magilingua_run"
    )
    assert oversized["error"]["code"] == "source_too_large"


@pytest.mark.asyncio
async def test_magilingua_component_unmount_removes_tool(
    magilingua_bin: Path,
) -> None:
    """Unmounting the component removes the tool and its registration."""
    ctx = await _mounted_harness(magilingua_bin)
    await ctx.components.unmount_component("magilingua-check-tool")
    assert ctx.tools.get("magilingua_check") is None
    assert ctx.tools.get("magilingua_run") is None
    assert ctx.components.get_component("magilingua-check-tool") is None
