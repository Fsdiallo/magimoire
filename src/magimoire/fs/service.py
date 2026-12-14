"""Abstract FileSystem Service Definition (ctx.fs)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any

from animas import Context, Service

from magimoire.agent.cancellation import AbortSignal
from magimoire.fs.patch import PatchHunk
from magimoire.fs.types import (
    FsDeleteOutcome,
    FsDirEntry,
    FsEditOutcome,
    FsEditRequest,
    FsError,
    FsInfo,
    FsMoveOutcome,
    FsPathInfo,
    FsTarget,
    FsVersion,
    FsWriteIntent,
    FsWriteOutcome,
)


class FileSystem(Service, ABC):
    """Abstract filesystem service registering as ``ctx.fs``."""

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx, "fs")

    @property
    def sandbox_mode(self) -> str | None:
        """Default sandbox confinement mode, or None when unconfined."""
        return None

    async def watch(
        self,
        target: FsTarget,
        changed: Callable[[Exception | None], None],
        signal: AbortSignal,
    ) -> Callable[[], Awaitable[None]]:
        """Observe changes to *target*; default raises FS_IO_ERROR."""
        del target, changed
        if signal.aborted:
            raise FsError("watch aborted", "FS_ABORTED")
        raise FsError(
            "Filesystem watching is not supported by this provider.",
            "FS_IO_ERROR",
        )

    @abstractmethod
    async def resolve(
        self, path: str, opts: Mapping[str, Any] | None = None
    ) -> FsTarget:
        """Resolve *path* into a stable target identity."""
        ...

    @abstractmethod
    def process_path(self, target: FsTarget) -> str:
        """Return canonical absolute path usable by child processes."""
        ...

    def process_path_from_host_path(self, host_path: str) -> str | None:
        """Map an absolute host path into this execution world, if shared."""
        del host_path
        return None

    @abstractmethod
    def file_url(self, target: FsTarget) -> str:
        """Return canonical ``file:`` URI for *target*."""
        ...

    @abstractmethod
    def contains(self, parent: FsTarget, child: FsTarget) -> bool:
        """Return True when *child* is *parent* or a descendant of it."""
        ...

    @abstractmethod
    async def stat(
        self, target: FsTarget, signal: AbortSignal | None = None
    ) -> FsInfo | None:
        """Return target metadata following symlinks, or None when absent."""
        ...

    @abstractmethod
    async def lstat(
        self,
        path: str,
        opts: Mapping[str, Any] | None = None,
        signal: AbortSignal | None = None,
    ) -> FsPathInfo | None:
        """Return path metadata without following a trailing symlink."""
        ...

    @abstractmethod
    async def read_text(
        self, target: FsTarget, signal: AbortSignal | None = None
    ) -> str:
        """Read and validate the whole file as UTF-8 text."""
        ...

    @abstractmethod
    async def stream_text(
        self, target: FsTarget, signal: AbortSignal | None = None
    ) -> AsyncIterator[str]:
        """Stream decoded UTF-8 text chunks for *target*."""
        ...

    @abstractmethod
    async def read_bytes(
        self,
        target: FsTarget,
        signal: AbortSignal | None,
        max_bytes: int,
    ) -> bytes:
        """Read raw bytes up to *max_bytes*, failing FS_TOO_LARGE if exceeded."""
        ...

    @abstractmethod
    async def read_byte_range(
        self,
        target: FsTarget,
        byte_range: Mapping[str, int],
        signal: AbortSignal | None = None,
    ) -> bytes:
        """Read raw byte slice ``[offset, offset + length)``."""
        ...

    @abstractmethod
    async def list_dir(
        self, target: FsTarget, signal: AbortSignal | None = None
    ) -> list[FsDirEntry]:
        """List direct directory children in deterministic name order."""
        ...

    @abstractmethod
    async def write_text(
        self,
        target: FsTarget,
        content: str,
        expected: FsWriteIntent | None = None,
        signal: AbortSignal | None = None,
        sandbox_policy: Any = None,
    ) -> FsWriteOutcome:
        """Atomically create or replace UTF-8 text."""
        ...

    @abstractmethod
    async def edit_text(
        self,
        target: FsTarget,
        edit: FsEditRequest,
        expected: Mapping[str, FsVersion] | None = None,
        signal: AbortSignal | None = None,
        sandbox_policy: Any = None,
    ) -> FsEditOutcome:
        """Atomically apply a literal search/replace edit."""
        ...

    @abstractmethod
    async def patch_text(
        self,
        target: FsTarget,
        hunks: Sequence[PatchHunk],
        expected: Mapping[str, FsVersion] | None = None,
        signal: AbortSignal | None = None,
        sandbox_policy: Any = None,
    ) -> FsEditOutcome:
        """Atomically apply parsed hunks to *target*."""
        ...

    @abstractmethod
    async def delete_file(
        self,
        target: FsTarget,
        expected: Mapping[str, FsVersion] | None = None,
        signal: AbortSignal | None = None,
        sandbox_policy: Any = None,
    ) -> FsDeleteOutcome:
        """Remove a regular file with optional version guard."""
        ...

    @abstractmethod
    async def move_file(
        self,
        source: FsTarget,
        destination: FsTarget,
        options: Mapping[str, Any] | None = None,
        signal: AbortSignal | None = None,
        sandbox_policy: Any = None,
    ) -> FsMoveOutcome:
        """Atomically publish *destination* from *source*, then remove *source*."""
        ...


__all__ = ["FileSystem"]
